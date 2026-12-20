#!/usr/bin/env python3
"""Installing and removing on a made-up TV: run in tests/Dockerfile."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile

sys.path.insert(0, "app")
import setup  # noqa: E402

T = tempfile.mkdtemp()
BIN = T + "/bin"
setup.ROOT, setup.HERE = T + "/couchclip", T + "/couchclip/app"
setup.ENGINE, setup.CONFIG = setup.ROOT + "/engine", setup.ROOT + "/config.json"
setup.PICCAP_OFF = setup.ROOT + "/piccap-off"
setup.INSTALL_ERROR = setup.ROOT + "/install-error.txt"
setup.HOOK = T + "/init.d/70-couchclip"
setup.APPS, setup.SERVICES = T + "/applications/", T + "/services/"
setup.ELEVATE = T + "/elevate-service"
setup.PICCAP = setup.SERVICES + "org.webosbrew.piccap.service"
setup.PICCAP_BOOT = T + "/init.d/piccapautostart"
setup.RING = T + "/ring"
OURS = setup.SERVICES + setup.SERVICE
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


def luna(uri, params, until):
    global asked, capturing
    if uri.endswith("dev/install"):
        for name, (mode, data) in ipk_files(params["ipkUrl"]).items():
            path = T + name.replace("./usr/palm", "")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)
            os.chmod(path, mode)
        return '{"state":"installed"}'
    if uri.endswith("dev/remove"):
        shutil.rmtree(setup.APPS + params["id"])
        shutil.rmtree(OURS)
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
        open(setup.RING + "/seg000001.ts", "w").close()
    return json.dumps({"elevated": True, "videoBackend": None if refuse else "libvtcapture_backend.so",
                       "uiBackend": "libhalgal_backend.so", "connected": asked > 2,
                       "replay": {"sound": sound, "soundDevice": "plughw:0,13" if asked > found else None}}) + "\r\n"


def attempt(*args):
    """What it printed, and why it stopped (None: it did not)."""
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            setup.install_and_note(*(args or [False]))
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
shutil.copytree("app", setup.HERE)
for folder in (setup.ENGINE, setup.PICCAP):
    os.makedirs(folder)
    shutil.copy(shutil.which("sleep"), folder + "/hyperion-webos")
shutil.copy("capture/services.json", setup.ENGINE)
os.makedirs(setup.RING)
script(setup.ELEVATE, "exit 0")
script(BIN + "/gst-launch-1.0", "exit 0")
os.environ["PATH"] = BIN + ":" + os.environ["PATH"]
os.makedirs(T + "/init.d")
piccap_config = {"address": "127.0.0.1", "port": 19400, "nv12": True, "autostart": True, "width": 384}
with open(setup.PICCAP + "/config.json", "w") as f:
    json.dump(piccap_config, f)

try:
    # The package: programs can run, and it names the service.
    info = json.load(open("app/appinfo.json"))
    with open(T + "/a.ipk", "wb") as f:
        f.write(setup.package(info))
    files = ipk_files(T + "/a.ipk")
    service = "./usr/palm/services/%s/" % setup.SERVICE
    assert files[service + "hyperion-webos"][0] == 0o755 and files[service + "services.json"][0] == 0o644
    assert json.loads(files[service + "services.json"][1])["id"] == setup.SERVICE
    assert setup.SERVICE.startswith(info["id"] + ".")
    assert json.loads(files["./usr/palm/packages/%s/packageinfo.json" % info["id"]][1])["services"] == [setup.SERVICE]

    # A TV without the encoder, or with PicCap on: nothing changes.
    script(BIN + "/gst-launch-1.0", "echo 'WARNING: erroneous pipeline: no element \"rvenc\"'; exit 1")
    assert "encoder" in attempt()[1]
    with open(setup.INSTALL_ERROR) as f:  # kept for a report
        assert "encoder" in f.read()
    script(BIN + "/gst-launch-1.0", "exit 0")
    os.symlink(TARGET, setup.PICCAP_BOOT)
    assert ask_piccap() and "PicCap is on" in attempt()[1]
    assert setup.piccap_capturing() and not os.path.exists(OURS) and not os.path.exists(setup.CONFIG)

    # The TV refuses the capture: PicCap is put back.
    refuse = True
    assert "did not start" in attempt(True)[1]
    assert setup.piccap_capturing() and os.readlink(setup.PICCAP_BOOT) == TARGET and piccap() == piccap_config
    assert not setup.running(OURS) and not os.path.exists(setup.HOOK) and not os.path.exists(setup.PICCAP_OFF)
    refuse = False

    # Lights: PicCap's settings, in PicCap's place. Again, as an update: the same.
    for _ in range(2):
        out, why = attempt(True)
        assert why is None and "lights: connected to 127.0.0.1" in out, (out, why)
        assert "sound: from plughw:0,13" in out, out
        assert not os.path.exists(setup.INSTALL_ERROR)
        assert config() == dict(piccap_config, replay=True, autostart=True)
        assert setup.running(OURS) and not setup.running(setup.PICCAP) and not os.path.lexists(setup.PICCAP_BOOT)
        assert not ask_piccap() and setup.running(setup.PICCAP), "asking for its status may not start the capture"
        assert os.access(setup.HOOK, os.X_OK)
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
    shutil.copytree("app", setup.HERE)
    os.makedirs(setup.ENGINE)
    shutil.copy(shutil.which("sleep"), setup.ENGINE + "/hyperion-webos")
    shutil.copy("capture/services.json", setup.ENGINE)
    out, why = attempt()
    assert why is None and "lights" not in out and config() == {"replay": True, "autostart": True}, (out, why)
    with contextlib.redirect_stdout(io.StringIO()):
        setup.remove()
    assert not setup.piccap_capturing() and not setup.running(OURS)
    print("ok   install and remove")
finally:
    for p in started:
        p.kill()
        p.wait()
    shutil.rmtree(T)
