#!/usr/bin/env python3
"""Installing and removing on a made-up TV: run in tests/Dockerfile."""
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

sys.path[:0] = ["app", "scripts"]
import ipk as packager  # noqa: E402
import server  # noqa: E402
import setup  # noqa: E402

T = tempfile.mkdtemp()
BIN = T + "/bin"
setup.ROOT = T + "/couchclip"
setup.CONFIG = setup.ROOT + "/config.json"
setup.PICCAP_OFF = setup.ROOT + "/piccap-off"
setup.INSTALL_ERROR = setup.ROOT + "/install-error.txt"
setup.PROGRESS = T + "/setup.json"
setup.HOOK = T + "/init.d/70-couchclip"
setup.APPS, setup.SERVICES = T + "/applications/", T + "/services/"
setup.ELEVATE = T + "/elevate-service"
setup.PICCAP = setup.SERVICES + "org.webosbrew.piccap.service"
setup.PICCAP_BOOT = T + "/init.d/piccapautostart"
setup.RING = T + "/ring"
OURS = setup.HERE = setup.SERVICES + setup.SERVICE
OLD_HOOK = "#!/bin/sh\nexec sh %s/app/run.sh\n" % setup.ROOT
TARGET = setup.PICCAP + "/piccapautostart"
started = []
asked = 0  # the lights connect a moment after the recorder starts
refuse = False  # the TV refuses the capture
capturing = False  # PicCap, while it runs
sound, found = "aac", 1  # the sound device is found a moment after the start


def script(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write("#!/bin/sh\n" + text)
    os.chmod(path, 0o755)


def run_engine(folder):
    """A process whose program is in this folder, as the real engines are."""
    if not setup.running(folder):
        started.append(subprocess.Popen([folder + "/hyperion-webos", "600"]))


def ipk_files(path):
    raw, files = open(path, "rb").read(), {}
    assert raw[:8] == b"!<arch>\n"
    at = 8
    while at < len(raw):
        name, size = raw[at:at + 16].strip().decode(), int(raw[at + 48:at + 58])
        files[name] = raw[at + 60:at + 60 + size]
        at += 60 + size + size % 2
    with tarfile.open(fileobj=io.BytesIO(files["data.tar.gz"])) as t:
        return {m.name: (m.mode, t.extractfile(m).read()) for m in t if m.isfile()}


def unpack(path):
    """What the TV does with a package. A new one starts without rights."""
    if os.path.exists(T + "/rights"):
        os.remove(T + "/rights")
    shutil.rmtree(OURS, ignore_errors=True)
    for name, (mode, data) in ipk_files(path).items():
        path = T + "/" + name.replace("usr/palm/", "")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        os.chmod(path, mode)


def luna(uri, params, until):
    global asked, capturing
    if uri.endswith("dev/install"):
        unpack(params["ipkUrl"])
        return '{"state":"installed"}'
    if uri.endswith("dev/remove"):
        shutil.rmtree(setup.APPS + params["id"])
        shutil.rmtree(setup.SERVICES + params["id"] + ".service")
        return "{}"
    if "piccap" in uri:
        if not setup.running(setup.PICCAP):
            capturing = piccap()["autostart"]
        if uri.endswith("/start"):
            capturing = True
        run_engine(setup.PICCAP)
        return json.dumps({"isRunning": capturing}) + "\r\n"
    if setup.running(setup.PICCAP) and capturing:
        raise AssertionError("both captures at once")
    asked = asked + 1 if setup.running(OURS) else 0
    run_engine(OURS)
    if not refuse:
        os.makedirs(setup.RING, exist_ok=True)
        open(setup.RING + "/seg000001.ts", "w").close()
    return json.dumps({"elevated": os.path.exists(T + "/rights"), "videoBackend": None if refuse else "libvtcapture_backend.so",
                       "uiBackend": "libhalgal_backend.so", "connected": asked > 2,
                       "replay": {"sound": sound, "soundDevice": "plughw:0,13" if asked > found else None}}) + "\r\n"


def attempt(*args):
    """What it printed, and why it stopped (None: it did not)."""
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            setup.main(*(args or ["install"]), IPK)
    except SystemExit as e:
        return out.getvalue(), str(e.code)
    return out.getvalue(), None


def piccap():
    with open(setup.PICCAP + "/config.json") as f:
        return json.load(f)


def ask_piccap():
    """As Glasshouse does: this starts its service, and tells whether it captures."""
    return json.loads(setup.luna("luna://%s/status" % setup.PICCAP_SERVICE, {}, None))["isRunning"]


def config():
    with open(setup.CONFIG) as f:
        return json.load(f)


setup.luna = luna
setup.stop_server = lambda: None
setup.time.sleep = lambda s, real=setup.time.sleep: real(min(s, 0.05))
setup.urllib.request.urlopen = lambda *a, **k: (_ for _ in ()).throw(
    setup.urllib.error.HTTPError("", 404, "", {}, None))
for folder in (setup.PICCAP, T + "/engine"):
    os.makedirs(folder)
    shutil.copy(shutil.which("sleep"), folder + "/hyperion-webos")
with contextlib.redirect_stdout(io.StringIO()):
    packager.main(T + "/engine", "1.2.3", T)
IPK = "%s/%s_1.2.3_all.ipk" % (T, setup.ID)
os.makedirs(setup.RING)
script(setup.ELEVATE, "[ \"$1\" = %s ] && touch %s/rights" % (setup.SERVICE, T))
script(BIN + "/gst-launch-1.0", "exit 0")
os.environ["PATH"] = BIN + ":" + os.environ["PATH"]
os.makedirs(T + "/init.d")
piccap_config = {"address": "127.0.0.1", "port": 19400, "nv12": True, "autostart": True, "width": 384}
with open(setup.PICCAP + "/config.json", "w") as f:
    json.dump(piccap_config, f)

try:
    # The package: programs can run, and everything names the same app and service.
    files = ipk_files(IPK)
    service = "usr/palm/services/%s/" % setup.SERVICE
    for name, mode in (("hyperion-webos", 0o755), ("run.sh", 0o755), ("services.json", 0o644)):
        assert files[service + name][0] == mode, name
    for name in ("server.py", "setup.py", "mp4cut.py", "phone.html", "live.html", "couchclip-save.sh", "ts2mp4.py",
                 "assets/icon130.png", "licenses/flatcc.txt", "licenses/hyperion-webos.txt"):
        assert service + name in files, name
    info = json.loads(files["usr/palm/applications/%s/appinfo.json" % setup.ID][1])
    assert (info["id"], info["version"]) == (setup.ID, "1.2.3")
    assert json.loads(files[service + "services.json"][1])["id"] == setup.SERVICE
    assert json.loads(files["usr/palm/packages/%s/packageinfo.json" % setup.ID][1])["services"] == [setup.SERVICE]
    # What a real TV wants: else it refuses the package, or every call to the service.
    assert re.match(r"[a-z0-9.]+$", setup.SERVICE) and setup.SERVICE.startswith(setup.ID + "."), setup.SERVICE
    for path, names in (("app/index.html", [setup.ID, setup.SERVICE]), ("app/run.sh", [setup.SERVICE]),
                        ("tools/tv-report.sh", [setup.ID, setup.SERVICE]), ("capture/src/settings.h", [setup.SERVICE])):
        with open(path) as f:
            text = f.read()
        assert all(name in text for name in names), path

    # What Homebrew Channel reads before it installs.
    with open("%s/%s.manifest.json" % (T, setup.ID)) as f:
        manifest = json.load(f)
    with open(IPK, "rb") as f:
        assert manifest["ipkHash"]["sha256"] == hashlib.sha256(f.read()).hexdigest()
    assert manifest["ipkUrl"].endswith("/releases/download/1.2.3/" + os.path.basename(IPK)) and manifest["rootRequired"]
    with open(T + "/repo.json") as f:
        listed, = json.load(f)["packages"]
    assert listed["manifest"] == manifest
    assert listed["fullDescriptionUrl"].endswith("/1.2.3/" + packager.DESCRIPTION)
    with open(packager.DESCRIPTION) as f:
        assert f.read().startswith("<p>"), "Homebrew Channel cuts off the first line of other text"
    os.mkdir(T + "/untagged")
    with contextlib.redirect_stdout(io.StringIO()):
        packager.main(T + "/engine", "c1f6fb0", T + "/untagged")
    assert len(os.listdir(T + "/untagged")) == 1, "only a release can be downloaded"

    # The app has words for everything that can go wrong.
    with open("app/index.html") as f, open("app/setup.py") as g:
        words, source = f.read(), g.read()
    kinds = re.findall(r'(?:Problem|give_up)\("(\w+)"', source) + re.findall(r'problem = "(\w+)"', source)
    assert len(kinds) > 8
    for kind in set(kinds) - {"nolights", "package"}:  # these two only from install-tv.sh
        assert "\n    %s: [" % kind in words[words.index("REFUSED = {"):], kind

    # A TV without the encoder, or with PicCap on: nothing changes.
    script(BIN + "/gst-launch-1.0", "echo 'WARNING: erroneous pipeline: no element \"rvenc\"'; exit 1")
    assert "encoder" in attempt()[1]
    with open(setup.INSTALL_ERROR) as f:  # kept for a report
        assert "encoder" in f.read()
    script(BIN + "/gst-launch-1.0", "exit 0")
    os.symlink(TARGET, setup.PICCAP_BOOT)
    assert ask_piccap() and "PicCap is on" in attempt()[1]
    assert setup.state() == {"ready": False, "problem": None, "piccap": True, "old": False}
    assert setup.piccap_capturing() and not os.path.exists(OURS) and not os.path.exists(setup.CONFIG)

    # The TV refuses the capture: PicCap is put back.
    refuse = True
    assert "did not start" in attempt("lights")[1]
    assert setup.piccap_capturing() and os.readlink(setup.PICCAP_BOOT) == TARGET and piccap() == piccap_config
    assert not setup.running(OURS) and not os.path.exists(setup.HOOK) and not os.path.exists(setup.PICCAP_OFF)
    refuse = False

    # Lights: PicCap's settings, in PicCap's place. Again, as an update: the same.
    for _ in range(2):
        out, why = attempt("lights")
        assert why is None and "lights: connected to 127.0.0.1" in out, (out, why)
        assert "sound: from plughw:0,13" in out, out
        assert not os.path.exists(setup.INSTALL_ERROR)
        assert config() == dict(piccap_config, replay=True, autostart=True)
        assert setup.running(OURS) and not setup.running(setup.PICCAP) and not os.path.lexists(setup.PICCAP_BOOT)
        assert not ask_piccap() and setup.running(setup.PICCAP), "asking for its status may not start the capture"
        # At boot the TV runs what the link leads to. It may not be left without the app.
        assert os.readlink(setup.HOOK) == OURS + "/run.sh" and os.access(setup.HOOK, os.X_OK)
        assert setup.state()["ready"]
    assert piccap() == dict(piccap_config, autostart=False)

    # An update keeps settings changed since.
    changed = dict(config(), address="10.0.0.9")
    with open(setup.CONFIG, "w") as f:
        json.dump(changed, f)
    found = 10 ** 6  # no sound device: it installs, and says so
    out, why = attempt()
    assert why is None and config()["address"] == "10.0.0.9" and "clips are silent" in out, (out, why)
    sound = None
    assert "sound: off" in attempt()[0]

    # Removing turns PicCap back on, and keeps clips and settings.
    with contextlib.redirect_stdout(io.StringIO()):
        setup.remove()
    assert setup.piccap_capturing() and os.readlink(setup.PICCAP_BOOT) == TARGET and piccap() == piccap_config
    assert not setup.running(OURS) and not os.path.exists(OURS) and not os.path.exists(setup.HOOK)

    # What an earlier version left behind brings it back too.
    setup.stop(setup.PICCAP)
    os.remove(setup.PICCAP_BOOT)
    setup.piccap_autostart(False)
    with open(setup.PICCAP_OFF, "w") as f:
        f.write(TARGET)
    with contextlib.redirect_stdout(io.StringIO()):
        setup.piccap_back()
    assert setup.piccap_capturing() and os.readlink(setup.PICCAP_BOOT) == TARGET and piccap() == piccap_config

    # PicCap off, also when its service runs: only recording, and removing does not bring it on.
    setup.stop(setup.PICCAP)
    setup.piccap_autostart(False)
    assert not ask_piccap()
    os.remove(setup.PICCAP_BOOT)
    os.remove(setup.CONFIG)
    out, why = attempt()
    assert why is None and "lights" not in out and config() == {"replay": True, "autostart": True}, (out, why)
    with contextlib.redirect_stdout(io.StringIO()):
        setup.remove()
    assert not setup.piccap_capturing() and not setup.running(OURS)
    print("ok   install and remove")

    def from_app(*args):
        """Homebrew Channel has unpacked the package, and the app sets it up."""
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                setup.main("setup", *args)
        except SystemExit:
            pass
        with open(setup.PROGRESS) as f:
            return json.load(f)

    sound, found = "aac", 1
    # From Homebrew Channel, with PicCap on: it asks first, and takes over the lights.
    with open(setup.PICCAP + "/config.json", "w") as f:
        json.dump(piccap_config, f)
    os.symlink(TARGET, setup.PICCAP_BOOT)
    setup.stop(setup.PICCAP)
    assert ask_piccap()
    unpack(IPK)
    assert setup.state() == {"ready": False, "problem": None, "piccap": True, "old": False}
    assert from_app() == {"error": "piccap"} and setup.piccap_capturing()
    refuse = True
    assert from_app("lights") == {"error": "recorder"} and setup.piccap_capturing() and not os.path.lexists(setup.HOOK)
    refuse = False
    assert from_app("lights") == {"done": True, "lights": True, "connected": True, "replaced": False,
                                  "sound": "found"}
    assert setup.state()["ready"] and not setup.running(setup.PICCAP) and not os.path.exists(setup.INSTALL_ERROR)

    # Homebrew Channel replaces the package, which takes its rights, and later removes it.
    class Ended(Exception):
        pass
    spawned = []

    def end(code):
        raise Ended
    real = server.subprocess.Popen, server.os._exit
    server.subprocess.Popen = lambda args, **k: spawned.append(args) if "update" in args else real[0](args, **k)
    server.os._exit = end
    seen = []

    def wait(seconds):
        seen.append(len(spawned))
        if len(seen) == 3:
            unpack(IPK)
        if len(seen) == 10:
            shutil.rmtree(OURS)
            shutil.rmtree(setup.APPS + setup.ID)
        if len(seen) == 12:  # only being replaced: PicCap may not come back for a moment
            unpack(IPK)
        if len(seen) == 20:
            assert os.path.lexists(setup.HOOK)
            shutil.rmtree(OURS)
            shutil.rmtree(setup.APPS + setup.ID)
    sleep, server.time.sleep = server.time.sleep, wait
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            server.watch_package()
        raise AssertionError("still watching")
    except Ended:
        pass
    finally:
        server.time.sleep = sleep
        server.subprocess.Popen, server.os._exit = real
    assert spawned == [[sys.executable, OURS + "/setup.py", "update"]] * 2, spawned
    assert seen[:5] == [0, 0, 0, 0, 1], "not before the new package is all there"
    assert 25 <= len(seen) <= 27
    assert not os.path.lexists(setup.HOOK) and not setup.running(OURS) and not os.path.exists(setup.RING)
    assert setup.piccap_capturing() and os.readlink(setup.PICCAP_BOOT) == TARGET and piccap() == piccap_config
    assert os.path.isdir(setup.ROOT + "/clips") and config()["address"] == "127.0.0.1"

    # An update gets its rights back.
    unpack(IPK)
    assert not os.path.exists(T + "/rights")
    setup.update()
    assert os.path.exists(T + "/rights")
    shutil.rmtree(OURS)
    shutil.rmtree(setup.APPS + setup.ID)

    # 0.3.0 had another name, and its programs next to the clips. It makes way, and those stay.
    setup.stop(setup.PICCAP)
    setup.piccap_off()
    for name in ("app/run.sh", "engine/hyperion-webos", "couchclip-save.sh", "ts2mp4.py", "clips/replay-1.mp4"):
        script(setup.ROOT + "/" + name, "")
    os.makedirs(setup.APPS + setup.OLD)
    os.makedirs(setup.SERVICES + setup.OLD + ".service")
    script(setup.HOOK, OLD_HOOK)
    unpack(IPK)
    assert setup.state() == {"ready": False, "problem": None, "piccap": False, "old": True}
    # If that fails, the earlier one has the lights again, and PicCap stays off.
    refuse = True
    assert from_app()["error"] == "recorder"
    assert not setup.piccap_on() and os.path.exists(setup.PICCAP_OFF), "PicCap next to the earlier CouchClip"
    assert not setup.running(OURS) and not os.path.islink(setup.HOOK) and os.path.isdir(setup.APPS + setup.OLD)
    os.remove(setup.INSTALL_ERROR)
    refuse = False
    found = 10 ** 6  # and here it does not know where the sound is
    assert from_app() == {"done": True, "lights": True, "connected": True, "replaced": True, "sound": "missing"}
    assert os.readlink(setup.HOOK) == OURS + "/run.sh" and setup.state()["ready"]
    assert not os.path.exists(setup.APPS + setup.OLD) and not os.path.exists(setup.SERVICES + setup.OLD + ".service")
    assert {"clips", "config.json", "piccap-off"} == set(os.listdir(setup.ROOT)), os.listdir(setup.ROOT)
    assert os.listdir(setup.ROOT + "/clips") == ["replay-1.mp4"]
    with contextlib.redirect_stdout(io.StringIO()):
        setup.remove()
    assert setup.piccap_capturing() and os.listdir(setup.ROOT + "/clips") == ["replay-1.mp4"]
    print("ok   set up from the app, updates, and the earlier name")
finally:
    for p in started:
        p.kill()
        p.wait()
    shutil.rmtree(T)
